import sys
sys.path.insert(0, ".")
from pipeline.dedup import _titles_match, _text_dedup_stories


class FakeStory:
    def __init__(self, title, topic, entities=None, relevance_score=0.5):
        self.title = title
        self.topic = topic
        self.entities = entities
        self.source = None
        self.duplicate_of = None
        self.id = None
        self.relevance_score = relevance_score
        self.base_score = relevance_score


def test_same_event_different_wording():
    s1 = FakeStory("Man arrested near Trump golf course after gun found in car", "us_news")
    s2 = FakeStory("Armed man arrested near Trump's golf course ahead of president's visit", "us_news")
    assert _titles_match(s1, s2)


def test_same_event_cross_topic():
    s1 = FakeStory("Trump orders new 15% tariff on key material for solar panels and microchips", "us_news")
    s2 = FakeStory("Solar stocks shine after Trump extends China tariffs to polysilicon products", "finance")
    assert _titles_match(s1, s2)


def test_different_events_same_entity():
    s1 = FakeStory("Spotify overtakes Melon to become South Korea's second-biggest streaming service", "music_tech")
    s2 = FakeStory("Spotify (SPOT) Stock Slips Despite Record Margin And Profit Surge", "finance")
    assert not _titles_match(s1, s2)


def test_different_events_different_topics():
    s1 = FakeStory("F.D.A. Approves Moderna's mRNA Flu Vaccine", "longevity_health")
    s2 = FakeStory("Salmonella outbreak linked to Mexican jalapenos sickens 345", "longevity_health")
    assert not _titles_match(s1, s2)


def test_market_talk_roundups_no_match():
    s1 = FakeStory("Energy & Utilities Roundup: Market Talk", "finance")
    s2 = FakeStory("Tech, Media & Telecom Roundup: Market Talk", "finance")
    assert not _titles_match(s1, s2)


def test_unrelated_anthropic_stories():
    s1 = FakeStory("Why is Anthropic destroying books? | Kathryn James", "ai_technology")
    s2 = FakeStory("Anthropic CEO Says His Employees Are a Bunch of Untrustworthy Rats", "ai_technology")
    assert not _titles_match(s1, s2)


def test_same_event_high_similarity():
    s1 = FakeStory("UN rights chief alarmed by rise in Iran executions since March", "world_news")
    s2 = FakeStory("UN rights chief says Iran executed at least 56 people since March", "world_news")
    assert _titles_match(s1, s2)


def test_text_dedup_keeps_best():
    stories = [
        FakeStory("OpenAI hack story version A", "ai_technology", relevance_score=0.9),
        FakeStory("OpenAI hack story version B", "ai_technology", relevance_score=0.5),
        FakeStory("Completely different story", "finance", relevance_score=0.7),
    ]
    result = _text_dedup_stories(stories)
    assert len(result) == 2
    titles = [s.title for s in result]
    assert "OpenAI hack story version A" in titles
    assert "Completely different story" in titles


def test_very_short_titles_no_match():
    s1 = FakeStory("AI news", "ai_technology")
    s2 = FakeStory("AI today", "ai_technology")
    assert not _titles_match(s1, s2)


def test_shared_entity_different_events_bezos():
    s1 = FakeStory("Consortium including Jeff Bezos advances talks for stake in Liverpool FC", "finance")
    s2 = FakeStory("From Billionaire Bunker to Beverly Hills: The properties that make up Jeff Bezos' 500 million real estate empire", "real_estate")
    assert not _titles_match(s1, s2)


def test_shared_entity_different_events_zuckerberg():
    s1 = FakeStory("Zuckerberg: AI's biggest risk is one entity with too much control", "ai_artificial_intelligence")
    s2 = FakeStory("Zuckerberg's yacht crew ignored a distress call, investigation finds", "world_news")
    assert not _titles_match(s1, s2)


def test_shared_entity_different_events_zuckerberg_ai_jobs():
    s1 = FakeStory("Zuckerberg: AI's biggest risk is one entity with too much control", "ai_artificial_intelligence")
    s2 = FakeStory("Workers are worried about AI taking their jobs, new survey finds", "ai_artificial_intelligence")
    assert not _titles_match(s1, s2)


def test_shared_product_suffix_not_grouped():
    s1 = FakeStory("Apple Vision Pro sales disappoint in first quarter", "music_streaming_tech")
    s2 = FakeStory("Apple announces new MacBook Pro with M5 chip", "music_streaming_tech")
    assert not _titles_match(s1, s2)


def test_same_drug_different_studies():
    s1 = FakeStory("Ozempic linked to lower risk of Alzheimer disease in new study", "glp1_weight_loss")
    s2 = FakeStory("Ozempic side effects: FDA adds new warning about intestinal blockage", "glp1_weight_loss")
    assert not _titles_match(s1, s2)


def test_same_event_near_identical_titles():
    s1 = FakeStory("Maura L. Gillison, Who Linked Throat Cancers to HPV, Dies at 61", "longevity_health")
    s2 = FakeStory("Dr. Maura L. Gillison, Who Linked Throat Cancers to HPV, Dies at 61", "longevity_health")
    assert _titles_match(s1, s2)


def test_same_event_meta_open_source():
    s1 = FakeStory("Meta makes Muse Spark 1.2 AI model open source", "ai_artificial_intelligence")
    s2 = FakeStory("Meta to open source its most powerful AI model as it takes swipe at OpenAI, Anthropic", "ai_artificial_intelligence")
    assert _titles_match(s1, s2)


def test_same_event_aoc_eggs():
    s1 = FakeStory("AOC opens up about freezing her eggs amid fertility struggles", "fertility")
    s2 = FakeStory("AOC reveals she froze her eggs, shares fertility journey", "fertility")
    assert _titles_match(s1, s2)


class _PickStory:
    def __init__(self, sid, base, body="", attempts=0, summary="", title="t"):
        self.id = sid
        self.base_score = base
        self.relevance_score = 0
        self.summary = summary
        self.title = title
        self.article_attempts = attempts
        self._body = body


def _patch_cache(monkeypatch, mapping):
    import pipeline.article_cache as AC
    monkeypatch.setattr(AC, "read_cached", lambda s: mapping.get(s.id, ""))


def test_a_proven_unreadable_story_loses_to_a_readable_sibling(monkeypatch):
    """The 0.25 body bonus alone could not overcome a base-score lead, so a hard
    block still won. 3 of 29 narrated NYT stories beat a sibling this way, one
    holding 9000 chars against NYT's zero, and shipped a 21-word segment."""
    from pipeline import dedup as D
    blocked = _PickStory(1, base=0.9, body="", attempts=2)
    readable = _PickStory(2, base=0.6, body="x" * 9000)
    _patch_cache(monkeypatch, {1: "", 2: "x" * 9000})
    assert D._cluster_pick_score(readable) > D._cluster_pick_score(blocked)


def test_a_story_nobody_tried_is_never_penalised(monkeypatch):
    """Predicting that a fetch WOULD fail is how a working publisher gets
    silently dropped. No attempt means no bonus, exactly as before - not a
    penalty."""
    from pipeline import dedup as D
    untried = _PickStory(1, base=0.9, body="", attempts=0)
    readable = _PickStory(2, base=0.6, body="x" * 9000)
    _patch_cache(monkeypatch, {1: "", 2: "x" * 9000})
    assert D._cluster_pick_score(untried) > D._cluster_pick_score(readable)


def test_the_penalty_does_not_override_a_large_base_score_gap(monkeypatch):
    """Source availability is a tie-breaker, not an override. A far better story
    still wins even though we cannot read it."""
    from pipeline import dedup as D
    blocked = _PickStory(1, base=1.0, body="", attempts=1)
    readable = _PickStory(2, base=0.3, body="x" * 500)
    _patch_cache(monkeypatch, {1: "", 2: "x" * 500})
    assert D._cluster_pick_score(blocked) > D._cluster_pick_score(readable)
