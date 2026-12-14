"""Dedup pair replay: same-event judgements persist across runs on a day.

The second listener's pool overlaps the first's heavily; a pair already judged
"same event" is story-truth, so it is replayed without an LLM call - the pick
still re-runs on the current listener's scores. Only undecided stories go to
the model, and new clusters are stored back as pairs.
"""
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from models.db import Base, DedupPair  # noqa: E402
from pipeline import dedup  # noqa: E402


class FakeStory:
    def __init__(self, id, title, topic="us_news", score=0.5, entities=None):
        self.id = id
        self.title = title
        self.topic = topic
        self.source = None
        self.duplicate_of = None
        self.relevance_score = score
        self.base_score = score
        self.entities = entities


@pytest.fixture
def pair_session(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine)
    monkeypatch.setattr("models.db.get_session", lambda: maker())
    # Reaching the LLM requires has_llm_key; tests stub the call itself.
    monkeypatch.setattr(dedup, "has_llm_key", lambda: True)
    return maker


def test_replay_drops_non_best_without_llm(pair_session, monkeypatch):
    """A stored pair whose members are both present collapses to the best,
    with no LLM call at all."""
    s1 = FakeStory(1, "Boeing wins Navy contract", score=0.9)
    s2 = FakeStory(2, "Boeing awarded Navy fighter deal", score=0.4)
    ps = pair_session()
    ps.add(DedupPair(episode_date="2026-09-30", story_a=1, story_b=2))
    ps.commit()
    ps.close()

    calls = []
    monkeypatch.setattr(dedup, "llm_complete_json",
                        lambda *a, **k: calls.append(1) or {"groups": []})
    out = dedup.llm_dedup_stories([s1, s2], skip_text_dedup=True,
                                  episode_date="2026-09-30")
    assert [s.id for s in out] == [1]
    assert calls == []


def test_replay_respects_current_scores(pair_session, monkeypatch):
    """The pair says 'same event'; the pick is this run's - a listener for whom
    the second source scores higher keeps it."""
    s1 = FakeStory(1, "Boeing wins Navy contract", score=0.3)
    s2 = FakeStory(2, "Boeing awarded Navy fighter deal", score=0.9)
    ps = pair_session()
    ps.add(DedupPair(episode_date="2026-09-30", story_a=1, story_b=2))
    ps.commit()
    ps.close()

    monkeypatch.setattr(dedup, "llm_complete_json", lambda *a, **k: {"groups": []})
    out = dedup.llm_dedup_stories([s1, s2], skip_text_dedup=True,
                                  episode_date="2026-09-30")
    assert [s.id for s in out] == [2]


def test_partial_cluster_does_not_drop_survivor(pair_session, monkeypatch):
    """If only one member of a stored pair survived this listener's filters,
    it must not be dropped."""
    s2 = FakeStory(2, "Boeing awarded Navy fighter deal", score=0.4)
    s3 = FakeStory(3, "Fed holds rates steady", score=0.6)
    ps = pair_session()
    ps.add(DedupPair(episode_date="2026-09-30", story_a=1, story_b=2))
    ps.commit()
    ps.close()

    monkeypatch.setattr(dedup, "llm_complete_json", lambda *a, **k: {"groups": []})
    out = dedup.llm_dedup_stories([s2, s3], skip_text_dedup=True,
                                  episode_date="2026-09-30")
    assert {s.id for s in out} == {2, 3}


def test_new_clusters_persist_as_pairs(pair_session, monkeypatch):
    """LLM clusters become stored pairs for the next run."""
    s1 = FakeStory(1, "NASA launches lunar probe", score=0.9,
                   entities='["nasa", "lunar probe"]')
    s2 = FakeStory(2, "NASA lunar probe lifts off", score=0.8,
                   entities='["nasa", "lunar probe"]')
    s3 = FakeStory(3, "Fed holds rates", score=0.7,
                   entities='["federal reserve", "interest rates"]')

    def fake_llm(prompt, **kw):
        # The batch lists stories by idx; group the two NASA stories together.
        return {"groups": [[0, 1]]}

    monkeypatch.setattr(dedup, "llm_complete_json", fake_llm)
    out = dedup.llm_dedup_stories([s1, s2, s3], skip_text_dedup=True,
                                  episode_date="2026-09-30")
    assert {s.id for s in out} == {1, 3}
    ps = pair_session()
    pairs = ps.query(DedupPair).filter_by(episode_date="2026-09-30").all()
    assert {(p.story_a, p.story_b) for p in pairs} == {(1, 2)}
    ps.close()
