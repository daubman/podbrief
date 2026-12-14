"""The scorer metric must not reward degrading the rest of the output.

The scorer prompt emits score, entities, summary and better_topic, but only the
score has ground truth. Grading on the score alone would let an optimizer win by
sharpening classification while quietly wrecking entity extraction.

Batch-native: production enriches ~20 stories per call and returns
{"stories": [...]}, so ground truth lives in _slice_gold - per-story checks
written by the loader from slice labels and single-story example labels.
"""
import json
import pytest
from pipeline.dspy_optimize import _scorer_metric


class _Pred:
    def __init__(self, results):
        self.results = results


def _ex(want=True):
    ex = type("Ex", (), {})()
    ex._label = "good" if want else "bad"
    ex._slice_gold = {7: {"kind": "score", "want": want}}
    return ex


def _p(id_=7, **kw):
    return _Pred(json.dumps({"stories": [dict({"id": id_}, **kw)]}))


def test_accepts_a_well_formed_high_score_for_a_good_example():
    assert _scorer_metric(_ex(), _p(score=0.8, entities=["Nvidia", "SpaceX", "Jensen Huang"]))


def test_rejects_all_generic_entities():
    assert not _scorer_metric(_ex(), _p(score=0.8, entities=["regulation", "policy"]))


def test_accepts_a_single_real_entity():
    """One correct entity is thin, not broken.

    Requiring two made entity COUNT dominate the metric and dropped the measured
    baseline to 21% on a balanced 38/38 set - below chance.
    """
    assert _scorer_metric(_ex(), _p(score=0.8, entities=["Six Flags"]))


def test_rejects_an_empty_entity_list():
    assert not _scorer_metric(_ex(), _p(score=0.8, entities=[]))


def test_rejects_unparseable_output():
    assert not _scorer_metric(_ex(), _Pred("not json at all"))


def test_a_missing_slice_is_a_miss_not_a_batch_zero():
    """A slice absent from the output costs that slice, not the batch.

    Until 2026-12-08 one missing slice returned False for the whole batch,
    while the trivial baseline was computed analytically and never risked the
    same penalty - a comparison no candidate could win (measured: candidates
    plateaued at 47% against a structurally-perfect 74% floor). Structural
    failures now count as a miss on that slice only.
    """
    ex = _ex()
    ex._slice_gold = {7: {"kind": "score", "want": True},
                      8: {"kind": "score", "want": False}}
    assert _scorer_metric(ex, _p(score=0.8, entities=["Nvidia"])) == 0.5
    # Every slice missing still scores zero - degradation is fully punished.
    ex2 = _ex()
    ex2._slice_gold = {9: {"kind": "score", "want": True}}
    assert not _scorer_metric(ex2, _p(score=0.8, entities=["Nvidia"]))


def test_scores_the_fraction_of_labeled_slices():
    ex = _ex()
    ex._slice_gold = {7: {"kind": "score", "want": True},
                      8: {"kind": "score", "want": False}}
    pred = _Pred(json.dumps({"stories": [
        {"id": 7, "score": 0.8, "entities": ["Nvidia"]},
        {"id": 8, "score": 0.8, "entities": ["Meta"]},
    ]}))
    assert _scorer_metric(ex, pred) == 0.5


def test_score_boundary_is_not_satisfied_by_both_labels():
    # 0.45 used to count as correct for good AND bad, so a model returning 0.45
    # for everything scored 100%.
    at_boundary = _p(score=0.45, entities=["Nvidia", "SpaceX"])
    assert _scorer_metric(_ex(want=True), at_boundary) == 1.0
    assert _scorer_metric(_ex(want=False), at_boundary) == 0.0


@pytest.mark.parametrize("n", [1, 6, 12])
def test_entity_count_within_range_is_accepted(n):
    ents = [f"Entity{i}" for i in range(n)]
    assert _scorer_metric(_ex(), _p(score=0.9, entities=ents))


def test_absurdly_long_entity_lists_are_rejected():
    assert not _scorer_metric(_ex(), _p(score=0.9, entities=[f"E{i}" for i in range(13)]))
