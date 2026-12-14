"""better_topic must be graded when the example carries a correction.

Listener flags supplied explicit corrections ("Should be real_estate not
us_news"), and wrong_topic was the single most common complaint. Grading only
the score would leave the field that causes those complaints untrained.

Batch-native: the correction arrives as a slice check - "topic_match" when a
reviewed row names the right topic, "topic" when a wrong_topic flag says
production's reroute was wrong without naming the right one.
"""
import json
from pipeline.dspy_optimize import _scorer_metric


class _Pred:
    def __init__(self, **kw):
        self.results = json.dumps({"stories": [dict({"id": 7}, **kw)]})


def _ex(gold):
    ex = type("Ex", (), {})()
    ex._label = "good"
    ex._slice_gold = {7: gold}
    return ex


ENTS = ["Zillow", "NWMLS", "Broker Public Portal"]


def test_correct_topic_passes():
    ex = _ex({"kind": "topic_match", "want": "real_estate"})
    assert _scorer_metric(ex, _Pred(score=0.7, entities=ENTS, better_topic="real_estate"))


def test_wrong_topic_fails_even_with_a_correct_score():
    ex = _ex({"kind": "topic_match", "want": "real_estate"})
    assert not _scorer_metric(ex, _Pred(score=0.7, entities=ENTS, better_topic="us_news"))


def test_label_and_key_forms_both_accepted():
    ex = _ex({"kind": "topic_match", "want": "longevity_health"})
    assert _scorer_metric(ex, _Pred(score=0.8, entities=ENTS, better_topic="Longevity Health"))


def test_wrong_topic_flag_wants_a_different_reroute():
    """A flag_wrong_topic slice says production's better_topic was wrong: the
    fix is emitting a DIFFERENT non-null reroute, not matching the flagged one
    and not staying silent."""
    ex = _ex({"kind": "topic", "logged": "us_news"})
    assert _scorer_metric(ex, _Pred(score=0.7, entities=ENTS, better_topic="local_news"))
    assert not _scorer_metric(ex, _Pred(score=0.7, entities=ENTS, better_topic="us_news"))
    assert not _scorer_metric(ex, _Pred(score=0.7, entities=ENTS, better_topic=None))


def test_wrong_topic_flag_on_a_null_log_wants_any_reroute():
    ex = _ex({"kind": "topic", "logged": None})
    assert _scorer_metric(ex, _Pred(score=0.7, entities=ENTS, better_topic="local_news"))
    assert not _scorer_metric(ex, _Pred(score=0.7, entities=ENTS, better_topic=None))
