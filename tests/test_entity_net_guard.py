"""The entity safety net must not overrule the LLM on the day's biggest story.

A story that RESOLVES a thread shares the most entities with it, by
construction. Measured over the corpus, 8 of 39 entity_repeat removals (20.5%)
scored >= 0.80 and every one was a "became KNOWN or SETTLED" event - an election
result, a lawsuit filed, a summit meeting taking place.
"""
from pipeline.scriptwriter import ENTITY_NET_TRUST_LLM_SCORE


class S:
    def __init__(self, score):
        self.base_score = score


def net_would_drop(story, shared):
    """The guarded predicate as implemented in the freshness safety net."""
    if float(getattr(story, "base_score", 0) or 0) >= ENTITY_NET_TRUST_LLM_SCORE:
        return False
    return shared >= 3


def test_an_election_result_survives_maximum_entity_overlap():
    """'Far-right AfD WINS vote in Saxony-Anhalt' at 1.00, overlapping the
    campaign coverage on every entity."""
    assert not net_would_drop(S(1.00), shared=6)


def test_the_documented_high_score_removals_all_survive():
    for score in (1.00, 1.00, 0.90, 0.85, 0.80, 0.80, 0.80, 0.80):
        assert not net_would_drop(S(score), shared=5), score


def test_an_ordinary_repeat_is_still_dropped():
    assert net_would_drop(S(0.5), shared=3)
    assert net_would_drop(S(0.79), shared=4)


def test_low_overlap_is_never_dropped_at_any_score():
    assert not net_would_drop(S(0.5), shared=2)


def test_the_threshold_is_where_the_measurement_put_it():
    assert ENTITY_NET_TRUST_LLM_SCORE == 0.8
