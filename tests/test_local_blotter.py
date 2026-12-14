"""Routine-incident stories inside local_news are DEMOTED, never removed.

Measured 2026-11-12 against 72 hand-labeled narrated local stories: the
classifier errs on the exceptional-scale boundary (a SWAT raid, a landmark
stabbing), which is why this demotes rather than filters - a wrongly judged
story must still be able to ship when it is the best local content.
"""
import pytest

from pipeline import local_blotter as B


@pytest.fixture(autouse=True)
def _clean_verdict_cache():
    """See tests/test_geo_filter.py - unmocked verdict writes pollute the
    dev DB and suppress the LLM call a later test asserts on."""
    yield
    try:
        from models.db import BlotterVerdict, get_session
        s = get_session()
        try:
            s.query(BlotterVerdict).filter(
                BlotterVerdict.story_id.in_(list(range(0, 20)))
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
    rows = [S(1, "local_news", 0.8), S(2, "local_news", 0.8)]
    assert B.apply_penalty(rows, {1}) == 1
    assert rows[0].relevance_score == 0.8 - B.BLOTTER_PENALTY
    assert rows[1].relevance_score == 0.8


def test_score_never_goes_negative():
    rows = [S(1, "local_news", 0.1)]
    B.apply_penalty(rows, {1})
    assert rows[0].relevance_score == 0.0


def test_a_demoted_story_can_still_ship():
    big = S(1, "local_news", 0.95)
    small = S(2, "local_news", 0.50)
    B.apply_penalty([big, small], {1})
    assert big.relevance_score > small.relevance_score


def test_no_llm_key_returns_nothing(monkeypatch):
    monkeypatch.setattr(B, "has_llm_key", lambda: False)
    assert B.flag_routine_incidents([S(1, "local_news")]) == set()


def test_non_local_stories_never_sent(monkeypatch):
    monkeypatch.setattr(B, "has_llm_key", lambda: True)
    called = []
    monkeypatch.setattr(B, "llm_complete_json",
                        lambda *a, **k: called.append(1) or {})
    assert B.flag_routine_incidents([S(1, "world_news")]) == set()
    assert not called, "a non-local pool must not cost a request"


def test_a_failed_call_degrades_to_no_change(monkeypatch):
    monkeypatch.setattr(B, "has_llm_key", lambda: True)

    def boom(*a, **k):
        raise RuntimeError("llm down")
    monkeypatch.setattr(B, "llm_complete_json", boom)
    assert B.flag_routine_incidents([S(1, "local_news")]) == set()


def test_flagging_most_of_the_pool_is_ignored(monkeypatch):
    """~38% of the narrated local pool was blotter-class on the hand labels.
    Above 60% the pass is miscalibrated, not decisive."""
    monkeypatch.setattr(B, "has_llm_key", lambda: True)
    rows = [S(i, "local_news") for i in range(10)]
    monkeypatch.setattr(B, "llm_complete_json",
                        lambda *a, **k: {"routine_incident_indices":
                                         list(range(8))})
    assert B.flag_routine_incidents(rows) == set()


def test_the_pass_runs_at_temperature_zero(monkeypatch):
    """A pure selection prompt must not sample."""
    seen = {}
    monkeypatch.setattr(B, "has_llm_key", lambda: True)

    def capture(*a, **k):
        seen.update(k)
        return {"routine_incident_indices": []}

    monkeypatch.setattr(B, "llm_complete_json", capture)
    B.flag_routine_incidents([S(1, "local_news")])
    assert seen.get("temperature") == 0
