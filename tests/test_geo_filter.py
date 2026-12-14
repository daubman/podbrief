"""Foreign-domestic stories are DEMOTED inside geographic topics, never removed.

78 "irrelevant" flags were this one shape - a Zimbabwe ferry, a Guinea
landslide, an Indonesian market fire - with Al Jazeera 17 of 78 and world_news
38 of 78. Measured against a control of stories the listeners rated +1, the
flagged set is called foreign-domestic 53.9% of the time against 12.5%
(separation +0.414); gating to the geographic topics lifts that to +0.467 and
removes every animal_nature error. It still misreads about 1 in 8 wanted
geographic stories, which is why this demotes rather than filters.
"""
import pytest

from pipeline import geo_filter as G


@pytest.fixture(autouse=True)
def _clean_verdict_cache():
    """flag_foreign_domestic writes verdicts to the dev DB through a path
    the tests do not mock - without cleanup, a cached verdict from an
    earlier test suppresses the LLM call a later test asserts on."""
    yield
    try:
        from models.db import GeoVerdict, get_session
        s = get_session()
        try:
            s.query(GeoVerdict).filter(
                GeoVerdict.story_id.in_(list(range(0, 20)))
            ).delete(synchronize_session=False)
            s.commit()
        finally:
            s.close()
    except Exception:
        pass


class S:
    def __init__(self, sid, topic, score=0.8, title="t"):
        self.id = sid
        self.topic = topic
        self.relevance_score = score
        self.title = title
        self.summary = ""


def test_penalty_only_moves_flagged_stories():
    rows = [S(1, "world_news", 0.8), S(2, "world_news", 0.8)]
    assert G.apply_penalty(rows, {1}) == 1
    assert rows[0].relevance_score == 0.8 - G.GEO_PENALTY
    assert rows[1].relevance_score == 0.8


def test_score_never_goes_negative():
    rows = [S(1, "world_news", 0.1)]
    G.apply_penalty(rows, {1})
    assert rows[0].relevance_score == 0.0


def test_a_demoted_story_can_still_ship():
    """The whole point of a penalty: a high-scoring foreign story outranks a
    mediocre domestic one even after the hit."""
    big = S(1, "world_news", 0.95)
    small = S(2, "world_news", 0.50)
    G.apply_penalty([big, small], {1})
    assert big.relevance_score > small.relevance_score


def test_only_geographic_topics_are_candidates():
    """A New Guinea snake is geographically foreign and topically WANTED."""
    assert set(G.GEO_TOPICS) == {"world_news", "us_news", "local_news"}
    assert "animal_nature" not in G.GEO_TOPICS
    assert "science_discovery" not in G.GEO_TOPICS


def test_no_llm_key_returns_nothing(monkeypatch):
    monkeypatch.setattr(G, "has_llm_key", lambda: False)
    assert G.flag_foreign_domestic([S(1, "world_news")], 1) == set()


def test_non_geographic_stories_are_never_sent(monkeypatch):
    monkeypatch.setattr(G, "has_llm_key", lambda: True)
    called = []
    monkeypatch.setattr(G, "llm_complete_json",
                        lambda *a, **k: called.append(1) or {})
    assert G.flag_foreign_domestic([S(1, "animal_nature")], 1) == set()
    assert not called, "a non-geographic pool must not cost a request"


def test_a_failed_call_degrades_to_no_change(monkeypatch):
    monkeypatch.setattr(G, "has_llm_key", lambda: True)
    monkeypatch.setattr(G, "_subscribed_topics", lambda u: "world_news")

    def boom(*a, **k):
        raise RuntimeError("llm down")
    monkeypatch.setattr(G, "llm_complete_json", boom)
    assert G.flag_foreign_domestic([S(1, "world_news")], 1) == set()


def test_flagging_most_of_the_pool_is_ignored(monkeypatch):
    """54% was the rate on stories the listeners actually disliked. Above 60%
    the pass is miscalibrated, not decisive."""
    monkeypatch.setattr(G, "has_llm_key", lambda: True)
    monkeypatch.setattr(G, "_subscribed_topics", lambda u: "world_news")
    rows = [S(i, "world_news") for i in range(10)]
    monkeypatch.setattr(G, "llm_complete_json",
                        lambda *a, **k: {"foreign_domestic_indices": list(range(8))})
    assert G.flag_foreign_domestic(rows, 1) == set()


def test_out_of_range_indices_are_discarded(monkeypatch):
    monkeypatch.setattr(G, "has_llm_key", lambda: True)
    monkeypatch.setattr(G, "_subscribed_topics", lambda u: "world_news")
    rows = [S(7, "world_news"), S(8, "world_news")]
    monkeypatch.setattr(G, "llm_complete_json",
                        lambda *a, **k: {"foreign_domestic_indices": [0, 99, -1]})
    assert G.flag_foreign_domestic(rows, 1) == {7}


def test_the_geo_pass_runs_at_temperature_zero(monkeypatch):
    """A pure selection prompt must not sample. Replaying the relevance prompt
    twice at 0.7 flipped 18% of 373 stories; at 0 it flipped none."""
    seen = {}
    monkeypatch.setattr(G, "has_llm_key", lambda: True)
    monkeypatch.setattr(G, "_subscribed_topics", lambda uid: "world_news")

    def capture(*a, **k):
        seen.update(k)
        return {"foreign_domestic_indices": []}

    monkeypatch.setattr(G, "llm_complete_json", capture)
    G.flag_foreign_domestic([S(1, "world_news")], 1)
    assert seen.get("temperature") == 0


def test_demoted_stories_are_marked(monkeypatch):
    """The penalty alone left no trace, so the firing rate lived in container
    logs and vanished with rotation - when it looked like it had climbed from
    13-26% to 43-48% there was no series to check against."""
    import pipeline.geo_filter as GF
    monkeypatch.setattr(GF, "get_session", lambda: None, raising=False)
    rows = [S(1, "world_news", 0.8), S(2, "world_news", 0.8)]
    for r in rows:
        r.geo_demoted = None
    GF.apply_penalty(rows, {1})
    assert rows[0].geo_demoted is True
    assert rows[1].geo_demoted is None


def test_marking_failure_never_breaks_the_demotion(monkeypatch):
    """A metrics write must not be able to cost an episode."""
    import pipeline.geo_filter as GF

    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr("models.db.get_session", boom)
    rows = [S(1, "world_news", 0.8)]
    rows[0].geo_demoted = None
    assert GF.apply_penalty(rows, {1}) == 1
    assert rows[0].relevance_score == 0.8 - GF.GEO_PENALTY
